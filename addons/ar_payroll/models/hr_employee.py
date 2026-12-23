from odoo import _, api, fields, models

from .hr_version import grant_payroll_officer_contract_access


class HrEmployee(models.Model):
    """The branch an accountant may record charges against.

    Exists because of a trap this project has already paid for once: `child_of` with an empty or
    zero id is not a safe "match nothing". `child_of [0]` RAISES, because Odoo resolves hierarchy
    through parent_path and department 0 has none, and `child_of []` is not a guaranteed
    non-match either. The record rule therefore uses `in` against a list computed here, where an
    empty list means nothing, definitively.

    Which departments this person BELONGS to, including everything under them: an accountant is
    not a manager.
    """
    _inherit = 'hr.employee'

    def _register_hook(self):
        super()._register_hook()
        grant_payroll_officer_contract_access(self)

    retail_charge_scope_ids = fields.Many2many(
        'hr.department',
        string="Branch Scope",
        compute='_compute_retail_charge_scope',
        help="This employee's own department and everything beneath it. A branch accountant may "
             "record deductions and advances only against people inside it.")

    @api.depends('department_id')
    def _compute_retail_charge_scope(self):
        for employee in self:
            employee.retail_charge_scope_ids = employee.department_id.sudo(
            )._retail_subtree()

    def _retail_unpayable_reason(self, insurance_wage=None):
        """Why this employee cannot be put on a payslip yet, or an empty string if they can.

        The employee-level half of what _retail_check_payable enforces at confirm time, kept
        here so that one definition answers both questions. The payroll run screens with it
        BEFORE creating anything -- a run that produced 136 payslips and then refused 25 of them
        at confirm time would leave 25 drafts nobody asked for -- and the payslip's own check
        calls it so the two can never drift apart.

        Payslip-level problems (no lines, a month already settled) stay on the payslip: they are
        not facts about the person. `insurance_wage` is the one exception: a payslip may carry its
        own (insurance often starts after hiring), and when it does, the file's is not needed.
        """
        self.ensure_one()
        version = self.sudo().version_id
        if not version:
            return _("no contract version on file")
        if not version.contract_date_start:
            return _("no contract start date, so no contract overlaps the period")
        if not version.wage:
            return _("no basic wage on file")
        # No status is "not insured": the owner keeps the status optional until insurance starts,
        # and nobody is insured today.
        if self.sudo().retail_insurance_status == 'insured' and not (
                insurance_wage or version.sudo().retail_insurance_wage):
            return _("insured but no insurance wage on file")
        return ''
