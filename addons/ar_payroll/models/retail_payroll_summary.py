import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


class RetailPayrollSummary(models.Model):
    """The month's payroll broken down by branch, for whoever has to agree the total.

    WHY THIS IS A REPORT AND NOT AN APPROVAL
    ----------------------------------------
    An earlier version of this model carried the decision as well: it was proposed, then approved
    or refused, and finance arrived on it directly. The decision has since moved out to
    retail.expense.approval, which is a module of its own, and what is left here is the part
    payroll actually owns -- the figures.

    The split is deliberate and it is about the entry point rather than the content. Finance opens
    an expense request, sees the total and the headline rows, and presses Full Detail to arrive
    here when it wants to. Nothing on this screen decides anything: the two buttons live on the
    request, so the question "was this approved, and by whom" has exactly one place to be asked.

    NOTHING IS STORED THAT THE PAYSLIPS ALREADY SAY
    -----------------------------------------------
    The branch rows are rebuilt on demand from the payslips rather than accumulated. Every input
    behind them can be corrected -- a payslip recomputed, an overtime record approved late -- and
    a breakdown that only ever grew would keep yesterday's answer next to today's with nothing to
    say which is which. The same reasoning as the attendance days, recorded there too.
    """
    _name = 'retail.payroll.summary'
    _description = 'Payroll Detail By Branch'
    _order = 'date_from desc, id desc'
    _rec_name = 'display_name'

    close_id = fields.Many2one(
        'retail.attendance.month.close', required=True, readonly=True, index=True,
        ondelete='cascade', string="Attendance Close")

    # Copied rather than related, and stored: the period this report speaks for must not follow a
    # later edit of the close, the same reason the attendance day stamps the policy it was judged
    # under.
    date_from = fields.Date(readonly=True, required=True)
    date_to = fields.Date(readonly=True, required=True)
    department_id = fields.Many2one(
        'hr.department', readonly=True, string="Branch",
        help="Empty means the whole company, matching the close this came from.")

    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True)
    company_id = fields.Many2one(
        'res.company', readonly=True, default=lambda self: self.env.company)

    line_ids = fields.One2many(
        'retail.payroll.summary.line', 'summary_id', readonly=True, string="By Branch")

    # compute_sudo throughout. Reading the figure and being allowed to read every payslip behind
    # it are separate questions -- the authority-versus-access distinction recorded three times in
    # this project now. Finance does hold read access on the payslips as well, but the report has
    # to work for anybody the request is shown to, not only for them.
    payslip_ids = fields.Many2many(
        'hr.payslip', 'retail_payroll_summary_slip_rel', 'summary_id', 'payslip_id',
        compute='_compute_figures', compute_sudo=True, string="Payslips In This Period")
    total_amount = fields.Monetary(
        compute='_compute_figures', compute_sudo=True, string="Total Payroll")
    employee_count = fields.Integer(compute='_compute_figures', compute_sudo=True)
    payslip_count = fields.Integer(compute='_compute_figures', compute_sudo=True)

    @api.depends('date_from', 'date_to', 'department_id')
    def _compute_figures(self):
        Payslip = self.env['hr.payslip'].sudo()
        for record in self:
            slips = Payslip.browse()
            if record.date_from and record.date_to:
                slips = record._retail_branch_payslips(Payslip.search(record._payslip_domain()))
            record.payslip_ids = slips
            record.payslip_count = len(slips)
            record.employee_count = len(set(slips.mapped('employee_id').ids))
            record.total_amount = self._code_total(slips, 'NET')

    @api.depends('date_from', 'date_to', 'department_id')
    def _compute_display_name(self):
        for record in self:
            scope = record.department_id.name or _("All branches")
            record.display_name = _("Payroll detail %(from)s to %(to)s (%(scope)s)",
                                    **{'from': record.date_from or '',
                                       'to': record.date_to or '', 'scope': scope})

    # The Finance request these rows were sent with. A month reopened and closed again after Finance
    # decided raises a new request, and that one gets rows of its own: rebuilt in place, the decided
    # request's Full Detail showed figures nobody had signed.
    expense_approval_id = fields.Many2one(
        'retail.expense.approval', readonly=True, copy=False, index='btree_not_null',
        string="Expense Request")

    # One report per request of a close, and one not yet sent with any.
    _one_summary_per_close = models.Constraint(
        'unique nulls not distinct (close_id, expense_approval_id)',
        "That month already has a payroll detail report.",
    )

    # ------------------------------------------------------------------ the figures

    @staticmethod
    def _code_total(slips, code):
        return sum(line.total for line in slips.mapped('line_ids') if line.code == code)

    def _payslip_domain(self):
        """The payslips this report speaks for: confirmed ones only. A draft
        or waiting payslip can still change, so it is not yet money the company owes; a cancelled
        one never will be."""
        self.ensure_one()
        domain = [
            ('date_from', '>=', self.date_from),
            ('date_from', '<=', self.date_to),
            ('state', '=', 'done'),
        ]
        return domain

    @staticmethod
    def _retail_slip_department(slip):
        """The branch the employee was in during the payslip's month, not today's: transferred
        after the close and before the payslip was confirmed, the whole month's pay moved to the
        new branch's request, while the attendance side kept it with the old one."""
        return slip.employee_id._retail_filed_department_on(slip.date_to)

    def _retail_branch_payslips(self, slips):
        """The payslips among `slips` that belong to this report's branch close."""
        self.ensure_one()
        if not self.department_id:
            # What the branches closed before it hold is theirs, not «All branches»'.
            held = set(self.close_id._retail_branches_closed_before().ids)
            if not held:
                return slips
            return slips.filtered(lambda slip: self._retail_slip_department(slip).id not in held)
        scope = set(self.close_id.department_scope_ids.ids)
        return slips.filtered(lambda slip: self._retail_slip_department(slip).id in scope)

    def _refresh_breakdown(self):
        """Rebuild the branch rows from the payslips, replacing whatever was there.

        The computed figures are invalidated first, and that is not a formality. They depend on
        the period and the branch, so nothing about creating a payslip inside that period tells
        Odoo to recompute them -- and the report is normally built the moment HR closes the month,
        which is BEFORE any payslip for it exists. Without this line it reads zero, caches the
        zero, and keeps answering zero for the rest of the request. Recalculate means go and look
        again, so it goes and looks again.
        """
        self.invalidate_recordset(
            ['payslip_ids', 'total_amount', 'employee_count', 'payslip_count'])
        Line = self.env['retail.payroll.summary.line'].sudo()
        for record in self:
            record.line_ids.sudo().unlink()
            buckets = {}
            Report = self.env['retail.salary.charge.report']
            for slip in record.payslip_ids:
                department = Report._branch_of(record._retail_slip_department(slip))
                bucket = buckets.setdefault(department.id or False, {
                    'department': department,
                    'slips': self.env['hr.payslip'].sudo().browse(),
                    'employees': set(),
                })
                bucket['slips'] |= slip
                bucket['employees'].add(slip.employee_id.id)
            rows = []
            for data in buckets.values():
                figures = [slip._retail_report_figures() for slip in data['slips']]

                def total(column):
                    return round(sum(f[column] for f in figures), 2)
                excluded_count = self.env['retail.payslip.line.exclusion'].sudo().search_count(
                    [('payslip_id', 'in', data['slips'].ids)])
                rows.append({
                    'summary_id': record.id,
                    'department_id': data['department'].id or False,
                    'employee_count': len(data['employees']),
                    'payslip_count': len(data['slips']),
                    'basic_amount': total('basic'),
                    'overtime_amount': total('overtime'),
                    'travel_amount': total('allowances'),
                    'gross_amount': total('gross'),
                    'charge_amount': -total('deductions'),
                    'insurance_amount': total('insurance'),
                    'tax_amount': total('tax'),
                    'employer_insurance_amount': total('employer_insurance'),
                    'cost_amount': total('cost'),
                    'total_amount': total('net'),
                    # Owner's rule: a tax or insurance line excluded by hand is flagged here so the
                    # accountant sees it, rather than the net simply reading higher than the formula
                    # alone would produce with no note about why.
                    'excluded_line_count': excluded_count,
                })
            Line.create(rows)
        return True

    # Who sees the Recalculate button; the rows are rebuilt in sudo, so the call checks it too.
    REFRESH_GROUPS = ('ar_payroll.group_payroll_officer', 'hr.group_hr_manager',
                      'ar_hr.group_finance_manager')

    def action_refresh(self):
        user = self.env.user
        if not (self.env.su or any(user.has_group(group) for group in self.REFRESH_GROUPS)):
            raise AccessError(_("Payroll recalculates the payroll summary."))
        self._refresh_breakdown()
        return True

    def headline_rows(self):
        """The branch rows, in the shape the expense request shows on its own screen.

        Built here rather than there because this module is the one that knows what a branch is.
        The expense module takes a label and an amount and asks no further questions.
        """
        self.ensure_one()
        return [{
            'name': line.department_id.name or _("No branch"),
            'amount': line.total_amount,
            'note': _("%(people)s employees, %(slips)s payslips",
                      people=line.employee_count, slips=line.payslip_count),
        } for line in self.line_ids]

    # ------------------------------------------------------------------ the way in

    def action_view_payslips(self):
        """Open the payslip screen that already exists, rather than restating it here."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Payslips In This Period'),
            'res_model': 'hr.payslip',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.payslip_ids.ids)],
        }

    @api.model
    def _for_close(self, close):
        """The report for a closed month, created the first time it is asked for."""
        # Not one kept for a request Finance already decided: those rows are that request's.
        existing = self.sudo().search([('close_id', '=', close.id), '|',
                                       ('expense_approval_id', '=', False),
                                       ('expense_approval_id.state', '=', 'to_approve')],
                                      limit=1)
        if existing:
            return existing
        summary = self.sudo().create({
            'close_id': close.id,
            'date_from': close.date_from,
            'date_to': close.date_to,
            'department_id': close.department_id.id or False,
        })
        summary._refresh_breakdown()
        _logger.info("retail payroll: built detail report %s for close %s",
                     summary.id, close.display_name)
        return summary


class RetailPayrollSummaryLine(models.Model):
    """One branch's share of the month, split the way the payslip is.

    The columns are the payslip's own rule codes rather than a parallel set of totals. A second
    definition of "overtime for the month" would disagree with the payslip the first time either
    changed alone, and the payslip is the one that gets paid.
    """
    _name = 'retail.payroll.summary.line'
    _description = 'Payroll Detail Row'
    _order = 'total_amount desc, id'

    summary_id = fields.Many2one(
        'retail.payroll.summary', required=True, ondelete='cascade', index=True)
    department_id = fields.Many2one('hr.department', string="Branch")
    employee_count = fields.Integer()
    payslip_count = fields.Integer()

    basic_amount = fields.Monetary(string="Basic")
    overtime_amount = fields.Monetary(string="Overtime")
    travel_amount = fields.Monetary(
        string="Travel & Transfer",
        help="What the approved travel and branch-transfer requests put on the payslips. There is "
             "no fixed monthly transport line any more: this is only money somebody approved.")
    gross_amount = fields.Monetary(string="Gross")
    charge_amount = fields.Monetary(
        string="Deductions",
        help="Every deduction on the payslips -- attendance, penalties, advances and insurance. "
             "Shown as it reaches the payslip, which is a subtraction, so a month with deductions "
             "carries a negative figure here. Tax is not here: it never reduces the employee's "
             "net (see Cost to the Company).")
    insurance_amount = fields.Monetary(string="Insurance (Employee)")
    tax_amount = fields.Monetary(
        string="Income Tax",
        help="The company's own liability, shown for information. Never deducted from the "
             "employee -- see Cost to the Company.")
    total_amount = fields.Monetary(string="Net")
    employer_insurance_amount = fields.Monetary(string="Insurance (Employer)")
    cost_amount = fields.Monetary(
        string="Cost to the Company",
        help="The gross, plus what only the company pays: its insurance share and the "
             "income tax it remits on the employee's behalf.")
    excluded_line_count = fields.Integer(
        string="Manual Exclusions",
        help="How many payslips in this branch had a tax or insurance line excluded by hand this "
             "month. Zero means every payslip here is the formula alone.")

    currency_id = fields.Many2one(
        'res.currency', related='summary_id.currency_id', readonly=True)
